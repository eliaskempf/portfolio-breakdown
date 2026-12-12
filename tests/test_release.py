"""Candidate promotion tests use invented archives and a fake GitHub API only."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import tarfile
from io import BytesIO
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def release_tools_importable(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))


spec = importlib.util.spec_from_file_location('release_promote', ROOT / 'tools/promote.py')
promote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(promote)
build_spec = importlib.util.spec_from_file_location('release_build', ROOT / 'tools/release.py')
release_build = importlib.util.module_from_spec(build_spec)
build_spec.loader.exec_module(release_build)


@pytest.mark.parametrize('source,documentation', [
    ('install.md', True), ('desktop-experiment.md', True), ('windows-desktop.md', False),
])
def test_relocated_bundle_guides_link_to_shipped_help_or_exact_source(tmp_path, source, documentation):
    import re
    from urllib.parse import urlsplit
    # Model the installed layout, without copying any source Markdown beside it.
    for page in (ROOT / 'docs/user').glob('*.md'):
        target = tmp_path / 'documentation' / ('index.html' if page.stem == 'index' else page.stem + '/index.html')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('<p>Synthetic packaged guide</p>')
    target = tmp_path / 'INSTALL.md'
    release_build.bundle_guide(ROOT / 'docs' / source, target, documentation=documentation)
    links = re.findall(r'\[[^\]\n]+\]\(([^\s)]+)\)', target.read_text())
    assert links
    for link in links:
        parsed = urlsplit(link)
        if parsed.scheme:
            if '/blob/' in link:
                revision = parsed.path.split('/blob/')[1].split('/')[0]
                assert len(revision) == 40 and all(c in '0123456789abcdef' for c in revision)
        else:
            assert documentation and parsed.path.startswith('documentation/')
            assert (tmp_path / parsed.path).is_file()
    if source == 'install.md':
        assert '(documentation/storage/index.html#backup)' in target.read_text()
        assert '(documentation/install/index.html#commands)' in target.read_text()
    assert 'source; internet required' in target.read_text()


@pytest.mark.parametrize('layout', ['stdlib', 'base-license', 'windows-base-license-txt'])
def test_notices_include_build_interpreter_license(tmp_path, monkeypatch, layout):
    from types import SimpleNamespace
    import sysconfig
    base = tmp_path / 'synthetic-python'
    stdlib = base / 'Lib'
    stdlib.mkdir(parents=True)
    destination = tmp_path / 'bundle'
    destination.mkdir()
    license_path = {'stdlib': stdlib / 'LICENSE.txt', 'base-license': base / 'LICENSE',
                    'windows-base-license-txt': base / 'LICENSE.txt'}[layout]
    license_text = 'Invented interpreter license — synthetic test text.'
    license_path.write_text(license_text, encoding='utf-8')
    monkeypatch.setattr(release_build, 'sys', SimpleNamespace(base_prefix=str(base)))
    monkeypatch.setattr(sysconfig, 'get_path', lambda name: str(stdlib))
    monkeypatch.setattr(release_build.metadata, 'distributions', lambda: [])
    release_build.notices(destination)
    assert '\n=== Python ===\n' + license_text in (destination / 'THIRD_PARTY_NOTICES.txt').read_text(encoding='utf-8')
    assert json.loads((destination / 'dependencies.json').read_text(encoding='utf-8')) == []


def test_notices_require_interpreter_license_not_checkout_license(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import sysconfig
    (tmp_path / 'LICENSE').write_text('Invented application license', encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(release_build, 'sys', SimpleNamespace(base_prefix=str(tmp_path / 'synthetic-python')))
    monkeypatch.setattr(sysconfig, 'get_path', lambda name: str(tmp_path / 'synthetic-python' / 'Lib'))
    monkeypatch.setattr(release_build.metadata, 'distributions', lambda: [])
    with pytest.raises(ValueError, match='Python license not found'):
        release_build.notices(tmp_path)
    assert not (tmp_path / 'THIRD_PARTY_NOTICES.txt').exists()


def test_preflight_stops_before_build_when_interpreter_license_is_missing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import sysconfig
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))
    monkeypatch.setattr(release_build, 'sys', SimpleNamespace(base_prefix=str(tmp_path / 'missing-python')))
    monkeypatch.setattr(sysconfig, 'get_path', lambda name: str(tmp_path / 'missing-python' / 'Lib'))
    monkeypatch.setattr(release_build.metadata, 'distributions', lambda: [])
    calls = []
    monkeypatch.setattr(release_build.subprocess, 'run', lambda *a, **kw: calls.append(a))
    with pytest.raises(ValueError, match='Python license not found'):
        release_build.preflight()
    assert calls == []


@pytest.mark.parametrize('tainted', [None, 'wheel', 'sdist'])
def test_package_check_inspects_content_inside_archives(tmp_path, tainted):
    private_path = b'/' + b'home/invented-person/portfolio'
    with zipfile.ZipFile(tmp_path / 'portfolio_breakdown-0.1.0-py3-none-any.whl', 'w') as wheel:
        wheel.writestr('portfolio_app/ui.py', private_path if tainted == 'wheel' else b'# Synthetic source')
        wheel.writestr('portfolio_breakdown-0.1.0.dist-info/licenses/LICENSE', b'Synthetic license')
    with tarfile.open(tmp_path / 'portfolio_breakdown-0.1.0.tar.gz', 'w:gz') as source:
        content = private_path if tainted == 'sdist' else b'Synthetic public documentation'
        member = tarfile.TarInfo('portfolio_breakdown-0.1.0/README.md')
        member.size = len(content)
        source.addfile(member, BytesIO(content))
    if tainted:
        with pytest.raises(ValueError, match='local user-directory path') as error:
            release_build.package_check(tmp_path)
        assert private_path.decode() not in str(error.value)
    else:
        release_build.package_check(tmp_path)


@pytest.mark.parametrize('runtime', ['_internal', '_internal-0123456789ab'])
def test_frozen_check_rejects_installer_provenance_and_private_app_content(tmp_path, monkeypatch, runtime):
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))
    package = tmp_path / runtime / 'portfolio_app'
    package.mkdir(parents=True)
    source = package / 'ui.py'
    source.write_text('# Synthetic application')
    release_build.frozen_check(tmp_path)
    metadata = tmp_path / runtime / 'invented.dist-info'
    metadata.mkdir()
    provenance = metadata / 'direct_url.json'
    provenance.write_text('{}')
    with pytest.raises(ValueError, match='installation provenance'):
        release_build.frozen_check(tmp_path)
    provenance.unlink()
    source.write_bytes(b'/' + b'home/invented-person/project')
    with pytest.raises(ValueError, match='local user-directory path'):
        release_build.frozen_check(tmp_path)


@pytest.mark.parametrize('windows', [False, True])
def test_bundle_archive_preserves_files_without_builder_ownership(tmp_path, windows):
    bundle = tmp_path / 'portfolio-app'
    bundle.mkdir()
    (bundle / 'example.txt').write_text('Invented application file')
    archive = release_build.archive_bundle(bundle, tmp_path / 'candidate', windows=windows)
    if windows:
        with zipfile.ZipFile(archive) as packaged:
            assert packaged.read('portfolio-app/example.txt') == b'Invented application file'
    else:
        with tarfile.open(archive) as packaged:
            assert all((m.uid, m.gid, m.uname, m.gname) == (0, 0, '', '') for m in packaged.getmembers())
            assert packaged.extractfile('portfolio-app/example.txt').read() == b'Invented application file'


def candidate(directory, platform='linux-x64'):
    directory.mkdir()
    version = '0.1.0'
    suffix = '.zip' if platform == 'windows-x64' else '.tar.gz'
    names = [f'portfolio-breakdown-{version}-{platform}{suffix}',
             f'portfolio_breakdown-{version}-py3-none-any.whl',
             f'portfolio_breakdown-{version}.tar.gz', 'THIRD_PARTY_NOTICES.txt', 'dependencies.json',
             f'portfolio-breakdown-{version}-docs.zip']
    if platform == 'windows-x64':
        names.append(f'portfolio-breakdown-{version}-windows-x64-setup.exe')
    if platform == 'linux-native-x64':
        names[0] = f'portfolio-breakdown-experimental_{version}_amd64.deb'
    docs_info = json.dumps(dict(source_sha='a' * 40, route='candidates/' + 'a' * 40 + '/', app_version=version,
        dirty=False, channel='candidate', files={'index.html': sha256(b'Invented guide').hexdigest()})).encode()
    files = {}
    for name in names:
        content = ('Synthetic candidate ' + name).encode()
        if name.endswith('-docs.zip'):
            with zipfile.ZipFile(directory / name, 'w') as archive:
                archive.writestr('build-info.json', docs_info)
                archive.writestr('index.html', b'Invented guide')
            content = (directory / name).read_bytes()
        else:
            (directory / name).write_bytes(content)
        files[name] = sha256(content).hexdigest()
    manifest = dict(schema=2, documentation=dict(source_sha='a' * 40,
                    route='candidates/' + 'a' * 40 + '/', build_info_sha256=sha256(docs_info).hexdigest()), version=version, commit='a' * 40, run_id='123', run_attempt='1',
                    platform=platform, lock_sha256='b' * 64, icon_ready=True, source_clean=True, files=files)
    (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    sums = dict(files, **{'manifest.json': sha256((directory / 'manifest.json').read_bytes()).hexdigest()})
    (directory / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in sums.items()))
    return directory


def verify(directory, **kwargs):
    return promote.verify_candidate(directory, **(dict(commit='a'*40, run_id='123', run_attempt=1, platform='linux-x64') | kwargs))


def test_candidate_checks_identity_and_every_checksum(tmp_path):
    folder = candidate(tmp_path / 'candidate')
    assert verify(folder)['version'] == '0.1.0'
    with pytest.raises(ValueError, match='identity'):
        verify(folder, commit='c'*40)
    with pytest.raises(ValueError, match='identity'):
        verify(folder, run_attempt=2)
    (folder / 'dependencies.json').write_text('changed after testing')
    with pytest.raises(ValueError, match='Checksum'):
        verify(folder)


def test_unapproved_artwork_blocks_publication(tmp_path):
    folder = candidate(tmp_path / 'candidate')
    manifest = json.loads((folder / 'manifest.json').read_text())
    manifest['icon_ready'] = False
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='artwork'):
        verify(folder)


def test_preliminary_candidates_still_require_exact_files_and_checksums(tmp_path):
    folder = candidate(tmp_path / 'candidate')
    manifest = json.loads((folder / 'manifest.json').read_text())
    manifest.update(icon_ready=False, source_clean=False)
    (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    sums = dict(manifest['files'], **{'manifest.json': sha256((folder / 'manifest.json').read_bytes()).hexdigest()})
    (folder / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in sums.items()))
    assert verify(folder, require_publishable=False)['icon_ready'] is False
    (folder / '.gitignore').write_text('*\n')
    with pytest.raises(ValueError, match='Unexpected candidate content'):
        verify(folder, require_publishable=False)
    (folder / '.gitignore').unlink()
    (folder / 'dependencies.json').write_text('altered')
    with pytest.raises(ValueError, match='Checksum'):
        verify(folder, require_publishable=False)


def test_artifacts_cannot_escape_extraction_directory(tmp_path):
    archive = tmp_path / 'unsafe.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        output.writestr('../outside', 'synthetic')
    with pytest.raises(ValueError, match='layout'):
        promote.safe_extract(archive, tmp_path / 'extract')
    assert not (tmp_path / 'outside').exists()


class FakeGitHub:
    def __init__(self, root):
        self.root = root
        self.mutations = []
        self.uploaded = {}
        self.run = dict(conclusion='success', status='completed', event='workflow_dispatch',
                        path='.github/workflows/candidate.yml', head_branch='main',
                        head_repository={'full_name': 'invented/project'}, head_sha='a'*40, run_attempt=1)
        self.artifacts = []
        for number, platform in enumerate(['linux-x64', 'windows-x64']):
            folder = candidate(root / platform, platform)
            shutil.make_archive(str(root / str(number)), 'zip', folder)
            self.artifacts.append(dict(id=number, name='candidate-' + platform, expired=False))
        self.native_folder = candidate(root / 'linux-native-x64', 'linux-native-x64')
        rewrite_candidate_manifest(self.native_folder, run_id='789')
        self.repack_native()
        self.native_run = dict(self.run, path='.github/workflows/desktop-experiment.yml')
        self.native_jobs = [dict(name=name, status='completed', conclusion='success',
                                run_attempt=1, head_sha='a' * 40) for name in
                            ['build-linux-x64', 'linux-compatibility-x11', 'linux-compatibility-wayland', 'accept-linux-x64', 'source-gate']]
        self.native_artifacts = [dict(id=3, name='candidate-linux-native-x64', expired=False)]
        self.browser_jobs = [dict(name=name, status='completed', conclusion='success', run_attempt=1, head_sha='a'*40)
                             for name in ['source-linux-x64', 'source-windows-x64', 'build-linux-x64', 'build-windows-x64',
                                          'accept-linux-x64-packaged-browser', 'linux-compatibility',
                                          *['accept-windows-x64-'+s for s in ['packaged-browser', 'native-startup',
                                                                                  'native-interaction', 'installer', 'installer-upgrade']]]]
        self.refresh_evidence()

    def evidence_archive(self, name, files, artifacts):
        matches = [a for a in artifacts if a['name'] == name]
        number = matches[0]['id'] if matches else 100 + len(list(self.root.glob('*.zip')))
        with zipfile.ZipFile(self.root/f'{number}.zip', 'w') as archive:
            for filename, content in files.items():
                archive.writestr(filename, content)
        if not matches:
            artifacts.append(dict(id=number, name=name, expired=False))

    def receipt(self, folder, name, stage, run, job, artifacts):
        manifest_path = folder/'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        receipt = dict(status='passed', source=manifest['commit'], source_clean=True, lock_sha256=manifest['lock_sha256'], stage=stage,
                       build_run=manifest['run_id'], build_attempt=manifest['run_attempt'], run_id=run,
                       run_attempt=str(job['run_attempt']), manifest_sha256=sha256(manifest_path.read_bytes()).hexdigest())
        self.evidence_archive(name, {'acceptance.json': json.dumps(receipt)}, artifacts)

    def refresh_evidence(self):
        from tempfile import TemporaryDirectory
        from test_candidate_test_runner import evidence, finish
        lock = json.loads((self.root/'linux-x64/manifest.json').read_text())['lock_sha256']
        for target in ['linux-x64', 'windows-x64']:
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                groups, results, nodes = evidence(folder)
                report = finish(folder, groups, results, nodes)
                report.update(source='a'*40, lock_sha256=lock, system='Windows' if target.startswith('windows') else 'Linux',
                              python='3.12.14', run_id='123', run_attempt='1')
                (folder/'results.json').write_text(json.dumps(report))
                (folder/'manifest.json').write_text(json.dumps(dict(source='a'*40, groups=groups)))
                (folder/'canonical.collection.json').write_text(json.dumps(dict(nodeids=nodes, skipped_browsers=[])))
                self.evidence_archive('source-evidence-'+target, {p.name:p.read_bytes() for p in folder.iterdir()}, self.artifacts)
        for job in self.browser_jobs:
            name = job['name']
            if name.startswith('accept-'):
                target = 'windows-x64' if 'windows' in name else 'linux-x64'
                self.receipt(self.root/target, 'acceptance-'+name.removeprefix('accept-'),
                             name.removeprefix('accept-'+target+'-'), '123', job, self.artifacts)
            elif name == 'linux-compatibility':
                self.receipt(self.root/'linux-x64', 'acceptance-linux-compatibility', 'packaged-browser', '123', job, self.artifacts)
        self.native_evidence(self.native_folder, 'linux-native-x64', '789', self.native_jobs, self.native_artifacts)

    def native_evidence(self, folder, target, run, jobs, artifacts):
        self.evidence_archive('source-reference', {'source.json':json.dumps(dict(source_run='123'))}, artifacts)
        for job in jobs:
            if job['name'].startswith('accept-'):
                self.receipt(folder, 'acceptance-'+target+'-native', 'native', run, job, artifacts)
            elif '-compatibility-' in job['name']:
                self.receipt(folder, 'acceptance-'+job['name'], 'native', run, job, artifacts)

    def repack_native(self):
        shutil.make_archive(str(self.root / '3'), 'zip', self.native_folder)

    def call(self, path, *, method='GET', body=None):
        if method != 'GET':
            self.mutations.append((path, body))
            return {'id': 42, 'draft': True}
        if path == '':
            return {'default_branch': 'main'}
        if path == '/actions/runs/123':
            return self.run
        if path.startswith('/actions/runs/123/artifacts'):
            return {'artifacts': self.artifacts}
        if path.startswith('/actions/runs/123/jobs'):
            return dict(total_count=len(self.browser_jobs), jobs=self.browser_jobs)
        if path == '/actions/runs/789':
            return self.native_run
        if path.startswith('/actions/runs/789/jobs'):
            return dict(total_count=len(self.native_jobs), jobs=self.native_jobs)
        if path.startswith('/actions/runs/789/artifacts'):
            return dict(artifacts=self.native_artifacts)
        from urllib.error import HTTPError
        raise HTTPError(path, 404, 'not found', {}, None)

    def download(self, artifact, destination):
        shutil.copy(self.root / f'{artifact}.zip', destination)

    def upload(self, release_id, path):
        self.uploaded[path.name] = path.read_bytes()


def material_files(api):
    with zipfile.ZipFile(BytesIO(api.uploaded['portfolio-breakdown-0.1.0-release-materials.zip'])) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_promotion_uploads_identical_tested_bytes(tmp_path):
    api = FakeGitHub(tmp_path)
    promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
    for platform in ['linux-x64', 'windows-x64']:
        suffix = '.zip' if platform == 'windows-x64' else '.tar.gz'
        name = f'portfolio-breakdown-0.1.0-{platform}{suffix}'
        assert api.uploaded[name] == (tmp_path / platform / name).read_bytes()
    assert api.mutations[-1][0] == '/releases/42'
    assert api.mutations[-1][1]['draft'] is False
    notes_url = 'https://github.com/invented/project/blob/' + 'a' * 40 + '/docs/user/releases.md'
    assert notes_url in api.mutations[-1][1]['body']
    assert '[Release and upgrade notes for v0.1.0]' in api.mutations[-1][1]['body']


def rewrite_candidate_manifest(folder, **changes):
    manifest = json.loads((folder / 'manifest.json').read_text())
    manifest.update(changes)
    (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    sums = dict(manifest['files'], **{'manifest.json': sha256((folder / 'manifest.json').read_bytes()).hexdigest()})
    (folder / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in sums.items()), encoding='utf-8')


@pytest.mark.parametrize('windows_attempt', ['1', '2'])
def test_failed_job_rerun_reuses_successful_platform_bytes(tmp_path, windows_attempt):
    api = FakeGitHub(tmp_path)
    api.run['run_attempt'] = 2
    folder = tmp_path / 'windows-x64'
    rewrite_candidate_manifest(folder, run_attempt=windows_attempt)
    shutil.make_archive(str(tmp_path / '1'), 'zip', folder)
    for job in api.browser_jobs:
        if 'windows-x64' in job['name'] and not job['name'].startswith('source-'):
            job['run_attempt'] = int(windows_attempt)
    api.refresh_evidence()
    promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
    for platform in ['linux-x64', 'windows-x64']:
        suffix = '.zip' if platform == 'windows-x64' else '.tar.gz'
        name = f'portfolio-breakdown-0.1.0-{platform}{suffix}'
        assert api.uploaded[name] == (tmp_path / platform / name).read_bytes()
    assert json.loads(material_files(api)['linux-x64/manifest.json'])['run_attempt'] == '1'


@pytest.mark.parametrize('changes', [dict(run_attempt='0'), dict(run_attempt='3'),
    dict(run_attempt='invalid'), dict(run_id='456'), dict(commit='c'*40)])
def test_rerun_never_accepts_invalid_attempt_or_another_run_source(tmp_path, changes):
    api = FakeGitHub(tmp_path)
    api.run['run_attempt'] = 2
    folder = tmp_path / 'linux-x64'
    rewrite_candidate_manifest(folder, **changes)
    shutil.make_archive(str(tmp_path / '0'), 'zip', folder)
    with pytest.raises(ValueError, match='identity'):
        promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
    assert api.mutations == []


def test_release_and_deployment_workflows_remain_manual():
    import yaml
    for name in ('candidate.yml', 'desktop-experiment.yml', 'publish.yml', 'docs-pages.yml'):
        path = ROOT / '.github/workflows' / name
        # BaseLoader preserves GitHub's literal "on" key instead of YAML 1.1 booleans.
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        assert set(workflow['on']) == {'workflow_dispatch'}, path.name


@pytest.mark.parametrize('name', ['ci.yml', 'docs.yml', 'maintenance.yml'])
def test_routine_workflow_triggers_and_permissions(name):
    import yaml
    workflow = yaml.load((ROOT / '.github/workflows' / name).read_text(), Loader=yaml.BaseLoader)
    events = workflow['on']
    expected = {'push', 'pull_request', 'workflow_dispatch'}
    if name == 'maintenance.yml':
        expected.add('schedule')
        assert events['schedule'] == [{'cron': '17 6 * * 1'}]
    assert set(events) == expected
    for event in ('push', 'pull_request'):
        assert events[event]['branches'] == ['main']
        assert 'tags' not in events[event]
        if name == 'maintenance.yml':
            assert set(events[event]['paths']) == {'pyproject.toml', 'uv.lock', '.github/workflows/maintenance.yml'}
        else:
            assert 'paths' not in events[event]  # Every PR receives CI and a docs impact review.
    permissions = {'contents': 'read'}
    if name == 'ci.yml':
        permissions['actions'] = 'read'  # Previous source receipts supply browser timings.
    assert workflow['permissions'] == permissions
    assert workflow['concurrency']['cancel-in-progress'] == 'true'
    assert 'github.event.pull_request.number || github.ref' in workflow['concurrency']['group']
    for job in workflow['jobs'].values():
        assert 'permissions' not in job
        for step in job.get('steps', []):
            if step.get('uses', '').startswith('actions/checkout@'):
                assert step['with']['persist-credentials'] == 'false'


@pytest.mark.parametrize('failure', ['expired', 'failed', 'fork', 'branch', 'workflow', 'different-platform-version'])
def test_invalid_candidate_never_creates_a_tag_or_release(tmp_path, failure):
    api = FakeGitHub(tmp_path)
    if failure == 'expired':
        api.artifacts[0]['expired'] = True
    elif failure == 'failed':
        api.run['conclusion'] = 'failure'
    elif failure == 'fork':
        api.run['head_repository']['full_name'] = 'elsewhere/project'
    elif failure == 'branch':
        api.run['head_branch'] = 'untested-branch'
    elif failure == 'workflow':
        api.run['path'] = '.github/workflows/other.yml'
    else:
        folder = tmp_path / 'windows-x64'
        manifest = json.loads((folder / 'manifest.json').read_text())
        manifest['version'] = '0.2.0'
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        shutil.make_archive(str(tmp_path / '1'), 'zip', folder)
    with pytest.raises(ValueError):
        promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
    assert api.mutations == []


@pytest.mark.parametrize('failure', [None, 'start', 'end', 'source', 'failed', 'attempt', 'duplicate', 'incomplete'])
def test_retained_native_job_uses_original_build_evidence(tmp_path, monkeypatch, failure):
    api = FakeGitHub(tmp_path)
    api.native_run['run_attempt'] = 2
    build = api.native_jobs[0]
    build.update(started_at='2026-01-01T10:00:00Z', completed_at='2026-01-01T10:10:00Z')
    original_build = dict(build)
    for job in api.native_jobs:
        job['run_attempt'] = 2
    api.refresh_evidence()
    original = dict(total_count=1, jobs=[original_build])
    if failure == 'start':
        original_build['started_at'] = '2026-01-01T09:00:00Z'
    elif failure == 'end':
        original_build['completed_at'] = '2026-01-01T09:10:00Z'
    elif failure == 'source':
        original_build['head_sha'] = 'b' * 40
    elif failure == 'failed':
        original_build['conclusion'] = 'failure'
    elif failure == 'attempt':
        original_build['run_attempt'] = 2
    elif failure == 'duplicate':
        original['jobs'].append(dict(original_build))
        original['total_count'] = 2
    elif failure == 'incomplete':
        original['total_count'] = 100
    base = api.call
    queried = []
    def call(path, **kwargs):
        if path == '/actions/runs/789/attempts/1/jobs?per_page=100':
            queried.append(path)
            return original
        return base(path, **kwargs)
    monkeypatch.setattr(api, 'call', call)
    if failure:
        with pytest.raises(ValueError, match='job evidence'):
            promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
        assert api.mutations == [] and api.uploaded == {}
    else:
        promote.promote(api, 'invented/project', '123', linux_native_run_id='789')
        manifest = json.loads(material_files(api)['linux-native-x64/manifest.json'])
        assert manifest['run_attempt'] == '1'
    assert len(queried) == 1


def test_complete_workspace_inventory_detects_nested_changes_and_removals(tmp_path):
    workspace = tmp_path / 'invented-workspace'
    (workspace / '.backups').mkdir(parents=True)
    (workspace / 'account-journal.json').write_text('{"invented":1}')
    (workspace / '.backups/original.json').write_text('{"invented":0}')
    original = release_build.workspace_hashes(workspace)
    assert set(original) == {'account-journal.json', '.backups/original.json'}
    (workspace / '.backups/original.json').write_text('{"invented":2}')
    assert release_build.workspace_hashes(workspace) != original
    (workspace / '.backups/original.json').unlink()
    assert release_build.workspace_hashes(workspace) != original
    with pytest.raises(ValueError, match='existing synthetic'):
        release_build.workspace_hashes(tmp_path / 'absent')


def test_workspace_preservation_refuses_links(tmp_path):
    (tmp_path / 'invented.txt').write_text('Invented')
    try:
        (tmp_path / 'linked.txt').symlink_to(tmp_path / 'invented.txt')
    except OSError:
        pytest.skip('Creating synthetic symlinks requires OS permissions')
    with pytest.raises(ValueError, match='links'):
        release_build.workspace_hashes(tmp_path)


def test_windows_setup_refuses_existing_install_before_any_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(release_build, 'windows_installation_present', lambda: True)
    monkeypatch.setattr(release_build.subprocess, 'run', lambda *a, **kw: pytest.fail('Must not run Setup'))
    with pytest.raises(ValueError, match='no existing'):
        release_build.windows_setup_smoke(tmp_path, tmp_path, tmp_path / 'evidence')
    assert not (tmp_path / 'evidence').exists()


def test_windows_setup_registration_guard_checks_both_hives_and_views(monkeypatch):
    from types import SimpleNamespace
    import sys
    calls = []
    def open_key(hive, key, reserved, access):
        calls.append((hive, key, access))
        raise FileNotFoundError
    registry = SimpleNamespace(HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2,
        KEY_WOW64_32KEY=32, KEY_WOW64_64KEY=64, KEY_READ=128, OpenKey=open_key)
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    assert not release_build.windows_installation_present()
    assert {(hive, access) for hive, _, access in calls} == {(1, 160), (1, 192), (2, 160), (2, 192)}
    identifier = calls[0][1].split('\\')[-1].removesuffix('_is1')
    assert 'AppId={' + identifier in (ROOT / 'packaging/windows.iss').read_text()
    assert 'AllowNoIcons=yes' in (ROOT / 'packaging/windows.iss').read_text()


@pytest.mark.parametrize('upgrade,failure', [
    (upgrade, failure) for upgrade in (False, True)
    for failure in (None, 'payload', 'reinstall', 'uninstall', 'browser', 'old-version', 'unrelated')
    if upgrade or failure not in {'old-version', 'unrelated'}
])
def test_setup_lifecycle_checks_exact_payload_preservation_and_cleans_failure(tmp_path, monkeypatch, failure, upgrade):
    """Model installer effects, including corruption and browser failure, without Windows."""
    from types import SimpleNamespace
    import sys
    candidate, reference = tmp_path / 'candidate', tmp_path / 'portable'
    candidate.mkdir(); reference.mkdir()
    current_version = release_build.tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
    installer = candidate / f'portfolio-breakdown-{current_version}-windows-x64-setup.exe'
    installer.write_bytes(b'Invented setup bytes')
    for name in ('portfolio-app.exe', 'Portfolio Breakdown.exe', 'LICENSE'):
        (reference / name).write_bytes(('Invented payload: ' + name).encode())
    previous_bundle = tmp_path / 'previous-portable'
    previous_bundle.mkdir()
    old_runtime = '_internal-0123456789ab'
    (previous_bundle / old_runtime / 'httptools/parser').mkdir(parents=True)
    (previous_bundle / old_runtime / 'httptools/parser/old.pyd').write_bytes(b'Invented retired parser')
    previous_setup = tmp_path / 'previous-setup.exe'
    previous_setup.write_bytes(b'Invented previous setup')
    owned = tmp_path / 'synthetic-owned'
    owned.mkdir()
    evidence = tmp_path / 'evidence'
    registered, calls = [False], []
    monkeypatch.setattr(release_build, 'mkdtemp', lambda **kwargs: str(owned))
    monkeypatch.setattr(release_build, 'windows_installation_present', lambda: registered[0])
    def seed(path):
        (path / '.backups').mkdir(parents=True)
        (path / 'holdings.csv').write_text('Invented holdings')
        (path / 'account-journal.json').write_text('Invented imported/corrected account history')
        (path / '.backups/old.json').write_text('Invented retained original')
    monkeypatch.setitem(sys.modules, 'history_package_smoke', SimpleNamespace(create_acceptance_workspace=seed))
    workspace = owned / 'preserved workspace ü'
    installation = owned / 'installed app é'
    monkeypatch.setattr(release_build.subprocess, 'check_output',
                        lambda *a, **kw: '0.0.0\n' if failure == 'old-version' else current_version + '\n')
    def run(command, **kwargs):
        calls.append(command)
        if command[0] in {str(installer), str(previous_setup)}:
            assert {'/NOICONS', '/TASKS=', '/NORESTART', '/RESTARTEXITCODE=3010'}.issubset(command)
            assert kwargs['cwd'] == owned and kwargs['timeout'] == 300
            reinstall = sum(c[0] == str(installer) for c in calls) > 1
            source = previous_bundle if command[0] == str(previous_setup) else reference
            shutil.copytree(source, installation, dirs_exist_ok=True)
            (installation / 'unins000.exe').write_bytes(b'Invented uninstaller')
            registered[0] = True
            if failure == 'payload' and source == reference:
                (installation / 'LICENSE').write_text('Unexpected changed payload')
            if failure == 'reinstall' and reinstall:
                (workspace / '.backups/old.json').unlink()
            if failure == 'unrelated' and source == reference:
                (installation / 'invented-user-file.txt').write_text('Unexpected changed file')
        elif command[0] == str(installation / 'unins000.exe'):
            assert '/NORESTART' in command
            for source in (reference, previous_bundle):
                for path in source.rglob('*'):
                    if path.is_file():
                        (installation / path.relative_to(source)).unlink(missing_ok=True)
            (installation / 'unins000.exe').unlink()
            for path in sorted(installation.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                if path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
            if not any(installation.iterdir()):
                installation.rmdir()
            registered[0] = False
            if failure == 'uninstall':
                (workspace / 'account-journal.json').write_text('Unexpected changed history')
        elif len(command) > 1 and command[1].endswith('package_smoke.py') and failure == 'browser':
            raise RuntimeError('Invented installed browser failure')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(release_build.subprocess, 'run', run)
    options = {'previous': (previous_setup, previous_bundle)} if upgrade else {}
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            release_build.windows_setup_smoke(candidate, reference, evidence, **options)
    else:
        release_build.windows_setup_smoke(candidate, reference, evidence, **options)
        assert not owned.exists()
    report = json.loads((evidence / 'setup-result.json').read_text())
    assert report['status'] == ('failed' if failure else 'passed')
    assert not registered[0]
    if failure and upgrade:
        assert (installation / old_runtime / 'httptools/invented-user-file.txt').is_file()
    else:
        assert not installation.exists()
    assert any(command[0].endswith('unins000.exe') for command in calls)
    if failure is None:
        assert sum(command[0] == str(installer) for command in calls) == 2
        assert any(len(command) > 2 and command[1].endswith('package_smoke.py') and command[2] == str(installation / 'portfolio-app.exe') for command in calls)
        assert any(len(command) > 2 and command[1].endswith('window_smoke.py')
                   and command[2:] == [str(installation / 'Portfolio Breakdown.exe'),
                                      '--evidence', str(evidence / 'installed-native')] for command in calls)
        assert len(report['workspace_before']) == 3


def test_portable_lifecycle_cleans_owned_child_after_startup_failure(monkeypatch):
    from types import SimpleNamespace
    import sys
    calls = []
    class Child:
        returncode = None
        def poll(self):
            return self.returncode
        def wait(self, timeout=None):
            self.returncode = 0
            return 0
    child = Child()
    def not_ready(*args):
        raise RuntimeError('Invented startup failure')
    monkeypatch.setitem(sys.modules, 'package_smoke', SimpleNamespace(wait_for_instance=not_ready))
    monkeypatch.setattr(release_build.subprocess, 'check_output', lambda *args, **kwargs: '0.2.0')
    monkeypatch.setattr(release_build.subprocess, 'Popen', lambda *args, **kwargs: child)
    monkeypatch.setattr(release_build.subprocess, 'run', lambda command, **kwargs: calls.append(command))
    with pytest.raises(RuntimeError, match='Invented startup'):
        release_build.portable_lifecycle_smoke(['invented-app.exe'])
    assert len(calls) == 1 and calls[0][-1] == '--stop'
    assert child.poll() == 0
