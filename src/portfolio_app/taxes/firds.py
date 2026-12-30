"""Public ESMA FIRDS full files. Only the snapshot date leaves the workspace.

For ISO 10962 CE (ETF), the fourth character is the distribution policy.
The asset attribute has no German tax meaning. Keep ambiguous and conflicting
policies distinct from a missing record. Never extract archive paths to disk.
"""
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.error import HTTPError
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from portfolio_app.market.acquisition import (
    Coverage, Capability, Failure, Provenance, Unavailable, read_source,
)
from portfolio_app.market.feeds import ESMA, public_feeds
from portfolio_app.market.instruments import valid_isin
from portfolio_app.market.transport import get_bytes
from portfolio_app.workspace.atomic_file import staged_text, replace_when_readers_close
from portfolio_app.workspace.storage import revision
from portfolio_app.workspace.workspace_lock import workspace_lock

REGISTER = 'https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files'
_CODES = {'G': 'Accumulating', 'I': 'Distributing', 'J': 'Mixed'}
# ISO 10962 CE attributes. X is unspecified. Do not infer a payout from
# position four alone when the remaining classification is malformed.
_ETF_CLASS = re.compile('CE[CMOX][GIJX][BCDEFKLMRVX][SUX]')
_POLICIES = {*_CODES.values(), 'Unknown', 'Conflict'}
_MAX_DOWNLOAD = 24 * 1024 * 1024
_MAX_XML = 256 * 1024 * 1024


def publication(year, today):
    """Last scheduled Saturday in the selected year through today."""
    end = min(date(year, 12, 31), today)
    return end - timedelta(days=(end.weekday() - 5) % 7)


def archive_url(day):
    return f'https://firds.esma.europa.eu/firds/FULINS_C_{day:%Y%m%d}_01of01.zip'


def parse_archive(payload: bytes, day: date) -> dict[str, str]:
    """Stream records and merge duplicate listings without choosing a venue."""
    policies = {}
    stamp = None
    with ZipFile(BytesIO(payload)) as archive:
        member, = archive.infolist()
        if member.filename != f'FULINS_C_{day:%Y%m%d}_01of01.xml' or member.file_size > _MAX_XML:
            raise ValueError('Unexpected FIRDS archive')
        with archive.open(member) as stream:
            # Namespace revisions differ between years. Only read the general
            # instrument attributes, never underlying or trading venue IDs.
            report, ns, parents = None, '', []
            for event, node in ET.iterparse(stream, events=('start', 'end')):
                if event == 'start':
                    if node.tag.endswith('}FinInstrmRptgRefDataRpt'):
                        if report is not None:
                            raise ValueError('Multiple FIRDS reports')
                        report = node
                        ns = node.tag.removesuffix('FinInstrmRptgRefDataRpt')
                    parents.append(node)
                    continue
                parents.pop()
                if node.tag == ns + 'RptHdr':
                    if stamp is not None or not parents or parents[-1] is not report:
                        raise ValueError('Unexpected FIRDS report header')
                    period, = node.findall(ns + 'RptgPrd')
                    published, = period.findall(ns + 'Dt')
                    stamp = published.text
                    if stamp != day.isoformat():
                        raise ValueError('Mismatched FIRDS report date')
                elif node.tag.endswith('}RefData'):
                    if not parents or parents[-1] is not report or node.tag != ns + 'RefData' or not stamp:
                        raise ValueError('Unexpected FIRDS record')
                    facts, = node.findall(ns + 'FinInstrmGnlAttrbts')
                    identity, = facts.findall(ns + 'Id')
                    classification, = facts.findall(ns + 'ClssfctnTp')
                    isin, code = identity.text or '', classification.text or ''
                    if code.startswith('CE') and isin and valid_isin(isin) == isin:
                        if not _ETF_CLASS.fullmatch(code) or len(identity) or len(classification):
                            raise ValueError('Invalid FIRDS ETF classification')
                        policy = _CODES.get(code[3], 'Unknown')
                        previous = policies.get(isin, 'Unknown')
                        if previous == 'Unknown':
                            policies[isin] = policy
                        elif policy not in (previous, 'Unknown'):
                            policies[isin] = 'Conflict'
                    report.clear()
    if stamp != day.isoformat() or not policies:
        raise ValueError('Missing or mismatched FIRDS report')
    return policies


def _check_same_publication(previous, current):
    """A repeat of a Saturday file must preserve coverage and known disagreements."""
    if not previous.keys() <= current.keys():
        raise Unavailable(Failure.INCOMPLETE)
    for isin, earlier in previous.items():
        if earlier not in ('Unknown', current[isin]) and current[isin] != 'Conflict':
            raise Unavailable(Failure.CONFLICT)


def _publication(day):
    if day.weekday() != 5 or day > date.today():
        raise ValueError('Expected a published FIRDS Saturday.')

    def load():
        payload = get_bytes(archive_url(day), hosts={'firds.esma.europa.eu'}, limit=_MAX_DOWNLOAD, timeout=25)
        return parse_archive(payload, day)

    def compare(source, policies, key, saved):
        if key == ('fund-policy', day):
            _check_same_publication(saved.value, policies)
        return False

    return public_feeds().read(Capability.REGISTER, 'fund-policy', day, 'CFI distribution policy',
                               {ESMA: load}, validate=lambda _: Coverage(published=day.isoformat()),
                               ttl=86400, timeout=55, size=lambda rows: len(rows)*160 + 128, copy=dict, compare=compare)


def download(day):
    return _publication(day).require()


@dataclass(frozen=True)
class Snapshot:
    as_of: date | None = None
    policies: dict[str, str] = field(default_factory=dict)
    failed_on: date | None = None
    source: Provenance | None = None


def cache_path(directory, year):
    return Path(directory) / '.cache' / 'tax' / f'firds-{year}.json'


def read_snapshot(directory, year):
    try:
        raw = json.loads(cache_path(directory, year).read_bytes())
        stamp = date.fromisoformat(raw['as_of']) if raw['as_of'] else None
        failed = date.fromisoformat(raw['failed_on']) if raw['failed_on'] else None
        policies = raw['policies']
        if (stamp and (stamp.year != year or stamp.weekday() != 5 or stamp > date.today())
                or failed and failed > date.today()
                or not isinstance(policies, dict) or bool(policies) != bool(stamp)
                or any(value not in _POLICIES for value in policies.values())):
            return Snapshot()
        source = read_source(raw.get('source'))
        if source and (source.provider != ESMA.id or source.coverage.published != str(stamp)):
            return Snapshot()
        return Snapshot(stamp, policies, failed, source)
    except (OSError, ValueError, TypeError, KeyError):
        return Snapshot()


def job_key(year):
    return ('tax-firds', year)


def request_snapshot(directory, year, cached, *, today=None, force=False, jobs=None, fetch=download):
    """One background job per workspace/year. Retain the last good reference on failure."""
    from portfolio_app.market.market_data import Refreshable, coordinator
    jobs = jobs or coordinator
    today = today or date.today()
    stamp = publication(year, today)
    path = cache_path(directory, year)
    key = job_key(year)
    if jobs.pending(directory, key):
        if force:
            jobs.refresh_pending(directory, key)
        return True
    if stamp.year != year or (not force and (cached.as_of == stamp or cached.failed_on == today)):
        return False

    def resolve(day, failed=None):
        if fetch is not download:
            return Snapshot(day, fetch(day), failed)
        result = _publication(day)
        return Snapshot(day, result.require(), failed, result.source)

    def work(refresh):
        expected = revision(path)
        previous_snapshot = read_snapshot(directory, year)
        if (previous_snapshot.as_of and previous_snapshot.as_of > stamp
                or not refresh and (previous_snapshot.as_of == stamp or previous_snapshot.failed_on == today)):
            return False
        updated = Snapshot(previous_snapshot.as_of, previous_snapshot.policies, today, previous_snapshot.source)
        try:
            incoming = resolve(stamp)
            if stamp == previous_snapshot.as_of:
                _check_same_publication(previous_snapshot.policies, incoming.policies)
            updated = incoming
        except (HTTPError, Unavailable) as exc:
            # Publication can lag behind the scheduled Saturday. Bound retries
            # and never replace fresher evidence with an older publication.
            previous = stamp - timedelta(days=7)
            missing = exc.code == 404 if isinstance(exc, HTTPError) else exc.reason == Failure.MISSING
            if (missing and previous.year == year
                    and (not previous_snapshot.as_of or previous_snapshot.as_of < previous)):
                try:
                    updated = resolve(previous, today)
                except Exception:
                    pass
        except Exception:
            pass
        body = dict(vars(updated), source=asdict(updated.source) if updated.source else None)
        with workspace_lock(directory):
            actual = revision(path)
            if actual != expected:
                # Another process finished first. Only a strictly newer
                # successful publication may supersede its snapshot.
                current = read_snapshot(directory, year)
                if actual is None or updated.failed_on or current.as_of and current.as_of >= updated.as_of:
                    return False
            path.parent.mkdir(parents=True, exist_ok=True)
            with staged_text(path, lambda handle: json.dump(body, handle, default=str)) as temp:
                replace_when_readers_close(temp, path)

    return jobs.request(directory, key, Refreshable(work, force)) or jobs.pending(directory, key)
