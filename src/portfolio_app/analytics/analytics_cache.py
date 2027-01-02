"""Small atomic, per-request cache for optional analytics providers."""
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock, RLock
from weakref import WeakValueDictionary
from portfolio_app.market.acquisition import fresh_request
from portfolio_app.workspace.workspace_lock import document_write
from portfolio_app.workspace.atomic_file import staged_text


def utc_now():
    return datetime.now(timezone.utc)


def source_retrieval(data):
    source = data.get('source')
    return source.get('retrieved', '') if isinstance(source, dict) else ''


def atomic_json(path: Path, value):
    _publish_json(path, lambda handle: json.dump(value, handle, allow_nan=False))


@document_write
def _publish_json(path: Path, write, version=None):
    # Check and replace under the same workspace barrier as external corrections.
    if version is not None and AnalyticsCache._version(path) != version:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with staged_text(path, write) as temporary:
        temporary.replace(path)
    return True


@dataclass(frozen=True)
class CachedResult:
    data: dict | None
    status: str
    fetched_at: str = ''
    note: str = ''
    _digest: bytes | None = field(default=None, compare=False, repr=False)
    _withheld: bool = field(default=False, compare=False, repr=False)


class ObservedCacheInput:
    """Keep a read-only snapshot's disk evidence for later freshness checks."""
    def __init__(self, result):
        self.result = result
        self._document = None
        # A successfully read or published snapshot already decoded these
        # exact bytes. Recheck the file content and expiry even on first use.
        if result._digest is not None:
            self._document = result._digest, dict(data=result.data, fetched_at=result.fetched_at,
                                                  attempted_at=result.fetched_at, error='')

    def read_document(self, path):
        content = path.read_bytes()
        digest = sha256(content).digest()
        saved = self._document
        if saved is not None and saved[0] == digest:
            return saved[1]
        entry = json.loads(content)
        if isinstance(entry, dict) and entry.get('data') == self.result.data:
            # Share the already held observations. Only the envelope and digest
            # need to outlive this check. Expiry is evaluated on every read.
            entry['data'] = self.result.data
            self._document = digest, entry
        return entry


class AnalyticsCache:
    def __init__(self, directory: Path | None = None, *, now=utc_now, expires=None, capture_digest=False,
                 retrieval=source_retrieval):
        self.directory, self.now = directory, now
        self.expires = expires
        self.retrieval = retrieval
        self.capture_digest = capture_digest
        self.memory = {}
        self._unsaved = {}
        self._save_lock = RLock()
        self._acquisitions = WeakValueDictionary()

    @property
    def has_unsaved(self):
        """A failed write may leave the only available observation in memory."""
        with self._save_lock:
            return bool(self._unsaved)

    @staticmethod
    def _version(path):
        try:
            stat = path.stat()
            return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
        except OSError as exc:
            return 'unavailable', exc.errno

    def _path(self, key):
        return self.directory / (sha256(key.encode()).hexdigest() + '.json') if self.directory else None

    def cached(self, key, *, ttl=timedelta(hours=24), observed=None, strict_read=False):
        """Read dated evidence without contacting a provider. Return the result and whether it is due."""
        path = self._path(key)
        entry = self.memory.get(key, {})
        content = None
        try:
            pending = self._unsaved.get(key)
            unsaved = pending is not None and pending[0] == self._version(path)
            if unsaved:
                entry = pending[1]
            elif path and observed is None and self.capture_digest:
                content = path.read_bytes()
                entry = json.loads(content)
            elif path:
                entry = observed.read_document(path) if observed is not None else json.loads(path.read_text())
            now = self.now()
            age = now - datetime.fromisoformat(entry['attempted_at'])
            data = entry.get('data')
            if data is not None and now < datetime.fromisoformat(entry['fetched_at']):
                return CachedResult(None, 'unavailable', _withheld=True), True
            cooldown = timedelta(minutes=15) if entry.get('error') else ttl
            due = not timedelta(0) <= age < cooldown
            if not due and data is not None and not entry.get('error'):
                # Keep the local write time for revision checks. Reading an
                # existing provider response cannot renew the input's age.
                delivery = self.retrieval(data)
                if delivery:
                    due = not timedelta(0) <= now - datetime.fromisoformat(delivery) < ttl
                if not due and self.expires:
                    due = self.expires(data, datetime.fromisoformat(delivery or entry['fetched_at']), now)
            status = 'unavailable' if data is None else 'stale' if due or entry.get('error') else 'cached'
            note = 'Analytics cache could not be saved.' if unsaved else entry.get('error', '')
            digest = None
            if content and status == 'cached' and note == '' and entry['attempted_at'] == entry['fetched_at']:
                digest = sha256(content).digest()
            return CachedResult(data, status, entry.get('fetched_at', ''), note, digest), due
        except OSError as exc:
            if strict_read and not isinstance(exc, FileNotFoundError):
                raise
            return CachedResult(None, 'unavailable'), True
        except (ValueError, KeyError, TypeError, AttributeError):
            return CachedResult(None, 'unavailable'), True

    def get(self, key, fetch, *, refresh=False, ttl=timedelta(hours=24), preserve_updates=False,
            before_fetch=None, validate_update=None):
        path = self._path(key)
        version = self._version(path) if path and preserve_updates else None
        pending = self._unsaved.get(key)
        try:
            previous, due = self.cached(key, ttl=ttl, strict_read=validate_update is not None)
        except OSError:
            # A sharing error cannot authorize replacement of unseen observations.
            return self.cached(key, ttl=ttl)[0]
        if not refresh and not due:
            return previous
        if before_fetch is not None:
            before_fetch(key, previous, due)
        guard = nullcontext()
        if version is not None:
            with self._save_lock:
                guard = self._acquisitions.get(key)
                if guard is None:
                    guard = self._acquisitions[key] = Lock()
        with guard, fresh_request(refresh):
            # Another reader may have acquired this same missing revision while
            # we waited. Explicit refreshes made after publication still fetch.
            if version is not None and (self._unsaved.get(key) is not pending or self._version(path) != version):
                return self.cached(key, ttl=ttl)[0]
            return self._fetch_and_store(key, path, fetch, previous, version, pending, ttl, validate_update)

    def _fetch_and_store(self, key, path, fetch, previous, version, pending, ttl, validate_update):
        stamp = self.now().isoformat()
        try:
            data = fetch()
            if not isinstance(data, dict):
                raise ValueError('Provider returned invalid analytics data')
            if validate_update is not None and previous.data is not None:
                validate_update(previous, data)
            entry = dict(data=data, fetched_at=stamp, attempted_at=stamp, error='')
            content = json.dumps(entry, allow_nan=False)
            result = CachedResult(data, 'fresh', stamp)
        except Exception:
            # Provider failures must not break valuations or expose raw responses.
            if previous._withheld:
                # The clock may recover. Only a successful refresh can replace this evidence.
                return replace(previous, note='Provider unavailable.')
            entry = dict(data=previous.data, fetched_at=previous.fetched_at,
                         attempted_at=stamp, error='Provider unavailable; cached data may be shown.')
            result = CachedResult(entry['data'], 'stale' if entry['data'] is not None else 'unavailable',
                                  entry['fetched_at'], entry['error'])
            content = None
        if not path:
            self.memory[key] = entry
            return result
        def write(handle):
            if content is None:
                # A failed provider may have raced a repair to malformed stale data.
                # Serialize that fallback only if it still owns the disk revision.
                json.dump(entry, handle, allow_nan=False)
            else:
                handle.write(content)

        with self._save_lock:
            try:
                if version is not None and self._unsaved.get(key) is not pending:
                    return self.cached(key, ttl=ttl)[0]
                if not _publish_json(path, write, version):
                    return self.cached(key, ttl=ttl)[0]
                self._unsaved.pop(key, None)
                if self.capture_digest and content is not None:
                    result = replace(result, _digest=sha256(content.encode('utf-8')).digest())
            except OSError:
                self._unsaved[key] = (version if version is not None else self._version(path), entry)
                result = CachedResult(result.data, result.status, result.fetched_at, 'Analytics cache could not be saved.')
        return result
