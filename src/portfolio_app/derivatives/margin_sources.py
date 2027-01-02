"""Read-only, user-requested IBKR account snapshots."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
import os
import re
import ssl
from time import monotonic

from portfolio_app.derivatives.derivative_types import currency, decimal
from portfolio_app.ledger.account_journal import MarginRequirement
from portfolio_app.market.acquisition import Failure, Unavailable, remaining_timeout, status_failure
from portfolio_app.market.transport import read_bounded
from portfolio_app.portfolio.holdings import DataError


_LIMIT = 2_000_000
_LOCAL = 'ibkr-local'
_SOURCE = 'IBKR · '


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate broker field.')
    return fields


def _invalid_constant(_):
    raise ValueError('Invalid JSON number.')


def _request(path, admission, reservation):
    """Only the fixed local Client Portal understands these authenticated GETs."""
    try:
        context = ssl.create_default_context(cafile=os.environ.get('IBKR_GATEWAY_CA') or None)
    except (OSError, ValueError):
        raise DataError('Check the IBKR Gateway certificate file.') from None
    deadline = monotonic() + 5
    connection = HTTPSConnection('localhost', 5000, timeout=5, context=context)
    try:
        connection.connect()
        if not ip_address(connection.sock.getpeername()[0]).is_loopback:
            raise Unavailable(Failure.DENIED)
        now = monotonic()
        connection.sock.settimeout(remaining_timeout(deadline - now))
        admission.charge(_LOCAL, now, reservation)
        if path == 'accounts':
            admission.charge('ibkr-accounts', now)
        connection.request('GET', '/v1/api/portfolio/' + path)
        connection.sock.settimeout(remaining_timeout(deadline - monotonic()))
        response = connection.getresponse()
        if response.status != 200:
            failure = status_failure(response.status, response.headers, datetime.now(timezone.utc))
            if response.status == 401:
                # The local user can sign back in without restarting the app.
                raise Unavailable(Failure.TEMPORARY, max(60, failure.retry_after))
            # IBKR documents a possible ten-minute IP penalty for rate limits.
            delay = 600 if response.status == 429 else 60
            raise Unavailable(failure.reason, max(delay, failure.retry_after))
        raw = read_bounded(response, limit=_LIMIT, deadline=deadline, clock=monotonic)
        if response.length not in (0, None):
            raise ValueError
        return json.loads(raw, parse_float=Decimal, parse_constant=_invalid_constant, object_pairs_hook=_unique_fields)
    finally:
        connection.close()


def _gateway(path, parse):
    """One explicit read. Share pacing and cooldowns, never private responses or IDs."""
    from portfolio_app.market.service import _ADMISSION

    if path != 'accounts' and not re.fullmatch('[A-Za-z0-9_-]+/summary', path):
        raise DataError('Select an IBKR account.')
    try:
        reservation = _ADMISSION.enter(_LOCAL, monotonic())
    except Unavailable:
        raise DataError('IBKR Gateway is busy or paused. Check access and try again later.') from None
    failure = None
    try:
        return parse(_request(path, _ADMISSION, reservation))
    except Unavailable as exc:
        failure = exc
        raise DataError('Margin request declined. Check access and try again later.') from None
    except DataError:
        failure = Unavailable(Failure.INVALID, 60)
        raise
    except (HTTPException, OSError, ValueError, ArithmeticError, RecursionError):
        failure = Unavailable(Failure.INVALID, 60)
        raise DataError('Could not read the margin source. Check the connection and certificate.') from None
    finally:
        _ADMISSION.leave(_LOCAL, monotonic(), failure)


def gateway_accounts(fetch=None):
    return _accounts(fetch('accounts')) if fetch is not None else _gateway('accounts', _accounts)


def _accounts(data):
    if not isinstance(data, list):
        raise DataError('Sign in to the local IBKR Client Portal Gateway.')
    accounts = tuple(dict.fromkeys(item['accountId'] for item in data if isinstance(item, dict)
                      and isinstance(item.get('accountId'), str) and re.fullmatch('[A-Za-z0-9_-]+', item['accountId'])))
    if not accounts:
        raise DataError('No accessible IBKR accounts.')
    return accounts


def _newer(existing: MarginRequirement, observed: datetime) -> bool:
    if existing.as_of > observed.date().isoformat():
        return True
    # A source can also be a manual note. Only interpret the timestamp
    # form written by BrokerSnapshot, and compare instants including offsets.
    if not existing.source.startswith(_SOURCE):
        return False
    stamp = existing.source.removeprefix(_SOURCE)
    if not re.match(r'\d{4}-\d{2}-\d{2}T', stamp):
        return False
    try:
        return datetime.fromisoformat(stamp) > observed
    except (TypeError, ValueError):
        raise DataError('Reconcile existing margin entries before importing a whole account total.') from None


@dataclass(frozen=True)
class BrokerSnapshot:
    initial: Decimal
    maintenance: Decimal
    unit: str
    observed: datetime

    def apply(self, journal, account):
        totals = [m for m in journal.margin_requirements if m.account_id == account]
        if len(totals) > 1 or any(m.position_id or m.currency != self.unit for m in totals):
            raise DataError('Reconcile existing margin entries before importing a whole account total.')
        if totals and _newer(totals[0], self.observed):
            raise DataError('A newer margin requirement is already recorded.')
        identity = totals[0].id if totals else f'account-total:{account}:{self.unit}'
        updated = MarginRequirement(identity, account, self.unit, self.initial, self.maintenance,
                                    self.observed.date().isoformat(), _SOURCE+self.observed.isoformat())
        others = tuple(m for m in journal.margin_requirements if m.account_id != account)
        return replace(journal, margin_requirements=others+(updated,))


def broker_snapshot(identifier, *, fetch=None, now=None):
    """Use only the universal account fields, never sum regulatory segment totals."""
    if not isinstance(identifier, str) or not re.fullmatch('[A-Za-z0-9_-]+', identifier):
        raise DataError('Select an IBKR account.')
    path = identifier + '/summary'

    def parse(value):
        return _snapshot(identifier, value, now)

    return parse(fetch(path)) if fetch is not None else _gateway(path, parse)


def _snapshot(identifier, value, now):
    now = now or datetime.now(timezone.utc)
    try:
        account = value['accountcode']
        if account.get('isNull') or account.get('isNone') or account['value'] != identifier:
            raise ValueError
        pair = [value[key] for key in ('initmarginreq', 'maintmarginreq')]
        unit = currency(pair[0]['currency'])
        if any(item.get('isNull') or item.get('isNone') or item['currency'] != unit
               or type(item['timestamp']) is not int for item in pair):
            raise ValueError
        initial, maintenance = (decimal(item['amount']) for item in pair)
        if not 0 <= maintenance <= initial:
            raise ValueError
        times = [datetime.fromtimestamp(item['timestamp']/1000, timezone.utc) for item in pair]
        if max(times) > now+timedelta(minutes=5) or max(times)-min(times) > timedelta(minutes=5):
            raise ValueError
        return BrokerSnapshot(initial, maintenance, unit, min(times))
    except (TypeError, KeyError, AttributeError, OSError, OverflowError, ValueError, DataError):
        raise DataError('Could not verify the IBKR account, currency, timestamp or margin amounts.') from None
