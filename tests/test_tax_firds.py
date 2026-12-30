"""Invented reference files only. No issuer or regulator requests."""
from datetime import date
from io import BytesIO
from urllib.error import HTTPError
from zipfile import ZipFile

import pytest

from portfolio_app.taxes import firds


DAY = date(2025, 12, 27)
ISIN = 'ZZ0000000010'


def archive(rows, stamp=DAY):
    records = ''.join(f'<RefData><FinInstrmGnlAttrbts><Id>{isin}</Id>'
                      f'<ClssfctnTp>{code}</ClssfctnTp></FinInstrmGnlAttrbts></RefData>'
                      for isin, code in rows)
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as stream:
        stream.writestr('FULINS_C_20251227_01of01.xml',
            f'<FinInstrmRptgRefDataRpt xmlns="urn:invented"><RptHdr><RptgPrd><Dt>{stamp}</Dt>'
            f'</RptgPrd></RptHdr>{records}</FinInstrmRptgRefDataRpt>')
    return buffer.getvalue()


@pytest.mark.parametrize('letters,expected', [('GG', 'Accumulating'), ('I', 'Distributing'),
    ('XG', 'Accumulating'), ('IX', 'Distributing'), ('X', 'Unknown'), ('J', 'Mixed'),
    ('IGI', 'Conflict'), ('GJX', 'Conflict')])
def test_share_class_consensus_across_venues(letters, expected):
    rows = [(ISIN, f'CEO{letter}ES') for letter in letters]
    payload = archive(rows + [('ZZ0000000020', 'ESVUFR'), ('bad', 'CEOGES')])
    assert firds.parse_archive(payload, DAY) == {ISIN: expected}


def test_reject_wrong_day_or_missing_classifications(monkeypatch):
    for payload in (archive([(ISIN, 'CEOGES')], date(2024, 1, 1)), archive([])):
        with pytest.raises(ValueError):
            firds.parse_archive(payload, DAY)
    monkeypatch.setattr(firds, '_MAX_XML', 5)
    with pytest.raises(ValueError, match='Unexpected'):
        firds.parse_archive(archive([(ISIN, 'CEOGES')]), DAY)


class Queue:
    work = None

    def pending(self, directory, key):
        return self.work is not None

    def request(self, directory, key, work):
        assert self.work is None
        self.work = work
        return True

    def finish(self):
        self.work()
        self.work = None


def test_coalesced_download_refresh_and_offline_recovery(tmp_path):
    queue = Queue()
    today = date(2025, 12, 30)
    assert firds.publication(2025, date(2026, 2, 1)) == DAY
    assert firds.publication(2026, date(2026, 1, 1)) == DAY

    def fetch(day):
        if day == DAY:
            raise HTTPError('https://example.invalid', 404, 'late', None, None)
        assert day == date(2025, 12, 20)
        return {ISIN: 'Accumulating'}

    def request(download, force=False):
        cached = firds.read_snapshot(tmp_path, 2025)
        return firds.request_snapshot(tmp_path, 2025, cached, today=today, jobs=queue,
                                      fetch=download, force=force)

    assert request(fetch) and request(fetch)
    queue.finish()
    earlier = firds.read_snapshot(tmp_path, 2025)
    assert earlier == firds.Snapshot(date(2025, 12, 20), {ISIN: 'Accumulating'}, today)
    assert not request(fetch)
    assert request(lambda day: {ISIN: 'Distributing'}, force=True)
    queue.finish()
    assert not request(fetch)
    assert request(lambda day: firds.parse_archive(b'bad', day), force=True)
    queue.finish()
    assert firds.read_snapshot(tmp_path, 2025) == firds.Snapshot(DAY, {ISIN: 'Distributing'}, today)
    firds.cache_path(tmp_path, 2025).write_text('{"incomplete": true}')
    assert firds.read_snapshot(tmp_path, 2025) == firds.Snapshot()


@pytest.mark.parametrize('outcome', ['timeout', 'older-success', 'queued'])
def test_firds_parallel_update_preserves_newer_publication(tmp_path, outcome):
    slow, fast = Queue(), Queue()

    def schedule(queue, day, loader):
        assert firds.request_snapshot(tmp_path, 2025, firds.read_snapshot(tmp_path, 2025),
            today=day, jobs=queue, force=True, fetch=loader)

    def publish_newer():
        schedule(fast, date(2025, 12, 30), lambda day: {ISIN: 'Distributing'})
        fast.finish()

    def delayed(day):
        if outcome == 'queued':
            pytest.fail('A newer publication was already saved')
        publish_newer()
        if outcome == 'timeout':
            raise TimeoutError
        return {ISIN: 'Accumulating'}

    schedule(slow, date(2025, 12, 23), delayed)
    if outcome == 'queued':
        publish_newer()
    slow.finish()
    assert firds.read_snapshot(tmp_path, 2025) == firds.Snapshot(DAY, {ISIN: 'Distributing'})
