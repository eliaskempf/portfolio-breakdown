"""Keyless delivery of the ECB's unchanged daily €STR observations."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from math import ceil
from urllib.parse import urlencode

from portfolio_app.market.acquisition import Failure, LocalLimit, Unavailable, header_items
from portfolio_app.market.official_feeds import _daily, _day
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.target_calendar import ESTR_START, FRANKFURT, check_estr, estr_edition
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.settings import state_path
from portfolio_app.workspace.atomic_file import staged_text
from portfolio_app.workspace.locking import write_lock

HOST = 'api.agentdatahub.de'
_SERIES = 'EST.B.EU000A2X2A25.WT'
_SOURCE = 'https://data.ecb.europa.eu/data/datasets/EST/' + _SERIES
_PUBLISHER = 'European Central Bank Data Portal'
_API = 'overnight-reference-rates'
_LIMIT = 40
_SECOND = 1_000_000
_DAY = 86400 * _SECOND


def _save(path, attempts, until=0):
    # No key, URL, response body or information about the study.
    data = json.dumps({'attempts_us': attempts, 'until': until})
    try:
        with staged_text(path, lambda handle: handle.write(data), sync=True) as staged:
            staged.replace(path)
    except OSError:
        raise Unavailable(Failure.BUSY) from None


def _reserve(path, now, stack):
    """Charge before I/O. Serialize one request per installation across processes."""
    stamp = (now - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1)
    try:
        stack.enter_context(write_lock(path.with_suffix('.lock'), blocking=False))
        try:
            with path.open('rb') as f:
                content = f.read(2049)
                if len(content) > 2048:
                    raise ValueError
                data = decode_json(content)
        except FileNotFoundError:
            data = {'attempts_us': [], 'until': 0}
        field = 'attempts' if 'attempts' in data else 'attempts_us'
        previous, until = data[field], data['until']
        if (set(data) != {field, 'until'} or type(until) is not int or until < 0 or len(str(until)) > 12
                or not isinstance(previous, list) or len(previous) > _LIMIT
                or any(type(t) is not int or t <= 0 for t in previous) or previous != sorted(previous)):
            raise ValueError
        if field == 'attempts':
            # Older receipts stored whole seconds. A request may have
            # started at the very end of the recorded second.
            previous = [(t + 1) * _SECOND - 1 for t in previous]
        if previous and previous[-1] > stamp:
            raise LocalLimit(Failure.LIMITED)
        attempts = [t for t in previous if stamp - t < _DAY]
        earliest = until * _SECOND
        if len(attempts) >= 2:
            earliest = max(earliest, attempts[-2] + _SECOND)
        if len(attempts) >= _LIMIT:
            earliest = max(earliest, attempts[0] + _DAY)
        if earliest > stamp:
            raise LocalLimit(Failure.LIMITED, (earliest - stamp) / _SECOND)
        attempts.append(stamp)
        _save(path, attempts)
        return attempts
    except Unavailable:
        raise
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        raise LocalLimit(Failure.BUSY) from None


def _next_month(now):
    return int((now.replace(day=1) + timedelta(days=32)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0).timestamp())


def _credit_stop(headers, received):
    """Return no signal, verified capacity (zero), or the latest monthly stop."""
    fields = {'x-credit-cost': [], 'x-free-tier-remaining': [], 'x-free-tier-reset': []}
    for key, value in header_items(headers or {}):
        if (name := key.lower()) in fields:
            fields[name].append(value.strip() if isinstance(value, str) else '')
    if not any(fields.values()):
        return None
    remaining = fields['x-free-tier-remaining']
    if (fields['x-credit-cost'] == ['1'] and len(remaining) == 1
            and remaining[0].isascii() and remaining[0].isdecimal()
            and len(remaining[0]) < 10 and int(remaining[0]) > 0):
        return 0
    until = _next_month(received)
    for raw in fields['x-free-tier-reset']:
        for value in raw.split(','):
            try:
                reset = datetime.fromisoformat(value.strip())
                if reset.tzinfo is not None:
                    until = max(until, ceil(reset.timestamp()))
            except (ValueError, OverflowError):
                continue
    return until


def _request(url, fetch, now, clock):
    path = state_path() / 'market' / 'agent-data-hub.json'
    with ExitStack() as stack:
        attempts = _reserve(path, now, stack)
        until = 0
        missing = False

        def inspect(headers):
            nonlocal until, missing
            stop = _credit_stop(headers, max(now, clock().astimezone(timezone.utc)))
            if stop is None:
                missing = True
            elif stop:
                until = stop
                _save(path, attempts, until)

        try:
            content = fetch(url, hosts={HOST}, limit=1024**2, timeout=10,
                            redirects=False, inspect_headers=inspect)
        except Unavailable as exc:
            if not isinstance(exc, LocalLimit) and (exc.reason == Failure.LIMITED or exc.retry_after):
                delay = exc.retry_after or 3600
                received = max(now, clock().astimezone(timezone.utc))
                _save(path, attempts, max(until, ceil(received.timestamp() + delay)))
            raise
        # A headerless throttle may be a per-second limit. A completed
        # delivery without quota information cannot confirm another credit.
        if missing:
            _save(path, attempts, _next_month(max(now, clock().astimezone(timezone.utc))))
        return content


def _point(row):
    if (set(row) != {'period', 'value'} or type(row['value']) not in {int, Decimal}
            or len(str(row['value'])) > 32 or not -10 < row['value'] < 100
            or Decimal(row['value']).as_tuple().exponent < -3):
        raise DataError('Invalid €STR observation.')
    return row['period'], row['value']


def parse_estr(content, now):
    """Require the full, identified ECB series, including its latest release."""
    try:
        doc = decode_json(content, parse_float=Decimal)
        data, answer = doc['data'], doc['answered_with']
        source, history = data['source'], data['history']
        if (doc['status'] != 'ok' or doc['apiId'] != _API or doc['trust'] != 'checked'
                or doc['licence_status'] != 'green' or doc['data_freshness'] != 'live'
                or doc['source_url'] != _SOURCE or source['source_url'] != _SOURCE
                or source['publisher'] != _PUBLISHER or data['country'] != 'EA'
                or data['series'] != f'Euro area, euro short-term rate €STR (European Central Bank, {_SERIES})'
                or data['frequency'] != 'D'
                or data['unit'] != '% per year' or answer['unit'] != data['unit']
                or answer['series'] != _API + ':EA' or answer['source'] != _PUBLISHER
                or answer['place_code'] != 'EA' or not isinstance(history, list)
                or data.get('truncated') or doc.get('truncated')):
            raise DataError('Unexpected €STR delivery or status.')
        due, _ = estr_edition(now)
        rows = _daily(map(_point, history), ESTR_START, due)
        latest = str(max(rows))
        if (type(data['available']['points']) is not int
                or data['available'] != {'from': str(ESTR_START), 'to': latest, 'points': len(rows)}
                or _point(data['latest']) != (latest, rows[max(rows)]) or answer['period'] != latest):
            raise DataError('Inconsistent €STR coverage.')
        checks = data['verification']['checks']
        if not checks or any(check['ok'] is not True or check['field'] != 'value'
                             or type(check['expected']) not in {int, Decimal}
                             or rows[_day(check['period'])] != check['expected'] for check in checks):
            raise DataError('Unverified €STR publication.')
    except (AttributeError, ArithmeticError, KeyError, TypeError, ValueError) as exc:
        raise DataError('Could not verify the ECB overnight history.') from exc
    check_estr(rows, ESTR_START, due, now)
    return rows


def estr_history(fetch, clock):
    """Fixed public request. No user-supplied values, symbols or dates."""
    now = clock().astimezone(timezone.utc)
    query = urlencode({'country': 'EA', 'from': ESTR_START, 'to': now.astimezone(FRANKFURT).date(), 'full': 1})
    content = _request(f'https://{HOST}/api/v1/call/{_API}?{query}', fetch, now, clock)
    return parse_estr(content, clock())
