"""Read-only, user-requested IBKR account snapshots."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
import json
import os
import re
import ssl

from portfolio_app.derivatives.derivative_types import currency, decimal
from portfolio_app.ledger.account_journal import MarginRequirement
from portfolio_app.portfolio.holdings import DataError


def _gateway(path):
    try:
        context = ssl.create_default_context(cafile=os.environ.get('IBKR_GATEWAY_CA') or None)
    except (OSError, ValueError):
        raise DataError('Check the IBKR Gateway certificate file.') from None
    connection = HTTPSConnection('localhost', 5000, timeout=5, context=context)
    try:
        connection.request('GET', '/v1/api/portfolio/' + path)
        response = connection.getresponse()
        if response.status != 200:
            raise DataError('Margin request declined. Check access and try again.')
        return json.loads(response.read(2_000_000), parse_float=Decimal)
    except (HTTPException, OSError, ValueError):
        raise DataError('Could not read the margin source. Check the connection and certificate.') from None
    finally:
        connection.close()


def gateway_accounts(fetch=_gateway):
    data = fetch('accounts')
    if not isinstance(data, list):
        raise DataError('Sign in to the local IBKR Client Portal Gateway.')
    accounts = tuple(dict.fromkeys(item['accountId'] for item in data if isinstance(item, dict)
                      and isinstance(item.get('accountId'), str) and re.fullmatch('[A-Za-z0-9_-]+', item['accountId'])))
    if not accounts:
        raise DataError('No accessible IBKR accounts.')
    return accounts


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
        if totals and totals[0].as_of > self.observed.date().isoformat():
            raise DataError('A newer margin requirement is already recorded.')
        identity = totals[0].id if totals else f'account-total:{account}:{self.unit}'
        updated = MarginRequirement(identity, account, self.unit, self.initial, self.maintenance,
                                    self.observed.date().isoformat(), 'IBKR · '+self.observed.isoformat())
        others = tuple(m for m in journal.margin_requirements if m.account_id != account)
        return replace(journal, margin_requirements=others+(updated,))


def broker_snapshot(identifier, *, fetch=_gateway, now=None):
    """Use only the universal account fields, never sum regulatory segment totals."""
    if not re.fullmatch('[A-Za-z0-9_-]+', identifier):
        raise DataError('Select an IBKR account.')
    value = fetch(identifier+'/summary')
    now = now or datetime.now(timezone.utc)
    try:
        if value['accountcode']['value'] != identifier:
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
