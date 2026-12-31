"""Durable automatic marks and bounded refresh, separate from manual/account facts."""
from contextvars import copy_context
from dataclasses import asdict, dataclass, field
from datetime import timedelta
import json
from pathlib import Path
from threading import Lock, Thread

from portfolio_app.market.acquisition import fresh_request
from portfolio_app.ledger import account_journal as ledger
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.derivatives.derivative_market import _known_product
from portfolio_app.derivatives.derivative_types import ESTIMATE_KINDS, PriceObservation
from portfolio_app.derivatives.eurex_quotes import fetch_quote, quote_terms
from portfolio_app.derivatives.futures_clock import EXCHANGE_ZONE, available_by, business_date, instant, utc_now
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.locking import write_lock
from portfolio_app.workspace.workspace_lock import workspace_lock

FILE = 'futures-quotes.json'
QUOTE_KINDS = ESTIMATE_KINDS | {'mark'}
TERMS_ERROR = 'Contract specifications differ from the saved delayed quotes.'


def _check_terms(contract, item):
    terms = quote_terms(contract)
    if 'terms' in item and item['terms'] != terms:
        raise DataError(TERMS_ERROR)
    return terms


def usable_quote(contract, quote, now):
    """Manual marks and settlements have their own eligibility rules."""
    if not isinstance(quote, PriceObservation) or not quote.quote_at or quote.kind not in QUOTE_KINDS:
        return False
    try:
        _known_product(contract)
    except DataError:
        return False
    stamp = instant(quote.quote_at)
    return (quote.contract_id == contract.id and business_date(stamp).isoformat() == quote.date
            and quote.date <= (contract.last_trade_date or contract.expiry)
            and available_by(quote, stamp, now + timedelta(seconds=5)))


@dataclass
class QuoteSnapshot:
    """Keep the last trade available even when a later estimate is superseded."""
    raw: dict
    latest: dict[str, dict[str, PriceObservation]] = field(default_factory=dict)
    disputed: set[PriceObservation] = field(default_factory=set)
    issues: dict[str, str] = field(default_factory=dict)

    def observe(self, quote, stamp):
        by_kind = self.latest.setdefault(quote.contract_id, {})
        previous = by_kind.get(quote.kind)
        if previous is not None:
            previous_time = instant(previous.quote_at)
            if stamp == previous_time and previous.price != quote.price:
                self.disputed.add(previous)
            if stamp <= previous_time:
                return
            self.disputed.discard(previous)
        by_kind[quote.kind] = quote

    def candidates(self):
        """A feed update can add settlement metadata to the same indicative price."""
        for cid, by_kind in self.latest.items():
            provisional = by_kind.get('provisional_settlement')
            indicative = by_kind.get('indicative')
            if (provisional and indicative and provisional.price == indicative.price
                    and instant(provisional.quote_at) == instant(indicative.quote_at)):
                yield cid, tuple(q for q in by_kind.values() if q is not indicative)
            else:
                yield cid, tuple(by_kind.values())


def read_quote_snapshot(directory, *, now=None, contracts=None):
    return _read(directory, index=True, now=now, contracts=contracts)


def read_quotes(directory):
    """Validate the cache without building a valuation index for polling or writes."""
    return _read(directory, index=False).raw


def _read(directory, *, index, now=None, contracts=None):
    path = Path(directory) / FILE
    if not path.exists():
        return QuoteSnapshot({'version': 1, 'contracts': {}})
    try:
        raw = json.loads(path.read_text())
        if raw['version'] != 1 or not isinstance(raw['contracts'], dict):
            raise ValueError('Unsupported quotes format')
        snapshot = QuoteSnapshot(raw)
        cutoff = now + timedelta(seconds=5) if now else None
        requested = {c.id: c for c in contracts} if contracts is not None else None
        for cid, item in raw['contracts'].items():
            accept = index and (requested is None or cid in requested)
            terms = None
            if accept and requested is not None:
                try:
                    terms = _check_terms(requested[cid], item)
                except DataError as exc:
                    snapshot.issues[cid] = str(exc)
                    accept = False
            # Older versions only read observations. Keep that list trade-only.
            for entries, kinds in ((item['observations'], ('mark',)), (item.get('estimates', []), ESTIMATE_KINDS)):
                if not isinstance(entries, list):
                    raise ValueError('Invalid quote history')
                for value in entries:
                    quote = PriceObservation(**value)
                    if quote.contract_id != cid or quote.kind not in kinds or not quote.quote_at:
                        raise ValueError('Invalid quote identity or time')
                    stamp = instant(quote.quote_at)
                    if business_date(stamp).isoformat() != quote.date:
                        raise ValueError('Quote business date differs')
                    if accept and terms and quote.date > terms['last_trade_date']:
                        # Old files have no binding. Do not mask an earlier valid trade.
                        snapshot.issues[cid] = TERMS_ERROR
                    elif accept and available_by(quote, stamp, cutoff):
                        snapshot.observe(quote, stamp)
            if item.get('attempted_at'):
                instant(item['attempted_at'])
            if item.get('next_attempt_at'):
                instant(item['next_attempt_at'])
        return snapshot
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise DataError('Cannot read saved futures quotes; records are retained.') from exc


def record_result(directory, contract, quote, error, *, attempted_at, now):
    if quote is not None and not usable_quote(contract, quote, now):
        raise DataError('Refresh returned an invalid exact-contract quote.')
    path = Path(directory) / FILE
    with workspace_lock(directory):
        raw = read_quotes(directory)
        item = raw['contracts'].setdefault(contract.id, {'observations': [], 'failures': 0})
        if quote is not None:
            # Keep v1 observation dictionaries readable by earlier versions.
            # This constrains reuse and never changes a legacy observation.
            item['terms'] = _check_terms(contract, item)
            entries = item['observations'] if quote.kind == 'mark' else item.setdefault('estimates', [])
            identity = (quote.kind, quote.quote_at, str(quote.price), quote.source)
            if not any((v['kind'], v['quote_at'], str(v['price']), v['source']) == identity for v in entries):
                entries.append(asdict(quote))
        if not item.get('attempted_at') or instant(item['attempted_at']) <= attempted_at:
            failures = item.get('failures', 0) + 1 if error else 0
            local = now.astimezone(EXCHANGE_ZONE)
            minutes = (5, 15, 60)[min(failures - 1, 2)] if failures else (
                5 if local.weekday() < 5 and 1 <= local.hour < 22 else 60)
            item.update(attempted_at=attempted_at.isoformat(), checked_at=now.isoformat(),
                        next_attempt_at=(now + timedelta(minutes=minutes)).isoformat(),
                        failures=failures, error=error)
        # The file retains observations itself. Avoid a full-file backup on every
        # poll; workspace backups still include this durable history.
        with staged_text(path, lambda f: f.write(json.dumps(raw, default=str, indent=2) + '\n'), sync=True) as temp:
            temp.replace(path)


def quote_due(item, now):
    try:
        return now >= instant(item['next_attempt_at']) or now < instant(item['attempted_at'])
    except (KeyError, ValueError, TypeError):
        return True


def _can_poll(contract, item, now, force):
    if not force and not quote_due(item, now):
        return False
    try:
        _check_terms(contract, item)
    except DataError:
        # Valuation reports the mismatch. The other contract's file, including
        # its retry state, is not ours to change even on an explicit refresh.
        return False
    return True


def active_contracts(journal, now, *, state=None):
    result = {}
    state = ledger.replay(journal) if state is None else state
    for balance in state.positions.values():
        if not balance.quantity or business_date(now).isoformat() > (balance.contract.last_trade_date or balance.contract.expiry):
            continue
        try:
            _known_product(balance.contract)
        except DataError:
            continue
        result[balance.contract.id] = balance.contract
    return result


class QuoteCollector:
    def __init__(self, *, fetch=fetch_quote, now=utc_now):
        self.fetch, self.now = fetch, now
        self._lock, self._workers, self._errors, self._failed_at = Lock(), {}, {}, {}

    def running(self, directory):
        with self._lock:
            worker = self._workers.get(str(Path(directory).resolve()))
            return bool(worker and worker.is_alive())

    def error(self, directory):
        with self._lock:
            return self._errors.get(str(Path(directory).resolve()), '')

    def schedule(self, directory, journal, *, demo=False, force=False, state=None):
        if demo or not journal:
            return False
        directory = Path(directory).resolve()
        key = str(directory)
        try:
            saved = read_quotes(directory)['contracts']
            if not any(_can_poll(contract, saved.get(cid, {}), self.now(), force)
                       for cid, contract in active_contracts(journal, self.now(), state=state).items()):
                return False
        except (DataError, OSError) as exc:
            with self._lock:
                self._errors[key] = str(exc)
            return False
        with self._lock:
            if self._workers.get(key) and self._workers[key].is_alive():
                return False
            if not force and key in self._failed_at and self.now() - self._failed_at[key] < timedelta(minutes=5):
                return False
            self._errors.pop(key, None)
            worker = Thread(target=copy_context().run, args=(self._run, directory, force), daemon=True)
            self._workers[key] = worker
            worker.start()
        return True

    def _run(self, directory, force):
        try:
            with write_lock(directory / '.futures-quotes.lock', blocking=False):
                journal, _ = ledger.load_journal(directory)
                saved = read_quotes(directory)['contracts']
                for cid, contract in active_contracts(journal, self.now()).items():
                    if not _can_poll(contract, saved.get(cid, {}), self.now(), force):
                        continue
                    attempted = self.now()
                    quote, error = None, ''
                    try:
                        with fresh_request(force):
                            quote = self.fetch(contract)
                    except (DataError, OSError, ValueError) as exc:
                        error = str(exc)
                    record_result(directory, contract, quote, error, attempted_at=attempted, now=self.now())
        except BlockingIOError:
            pass
        except Exception as exc:
            with self._lock:
                self._errors[str(directory)] = str(exc)
                self._failed_at[str(directory)] = self.now()


collector = QuoteCollector()
