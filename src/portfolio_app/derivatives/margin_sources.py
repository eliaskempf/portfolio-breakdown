"""Read-only, user-requested IBKR account snapshots and Eurex single-contract simulations."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
import json
import os
import re
import ssl

from portfolio_app.derivatives.derivative_market import _known_product
from portfolio_app.derivatives.derivative_types import currency, decimal
from portfolio_app.ledger.account_journal import MarginRequirement
from portfolio_app.portfolio.holdings import DataError


def _read(connection, method, path, *, headers=None, body=None):
    """Fixed destinations only. Never follow redirects, forward headers or expose raw responses."""
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        if response.status != 200:
            raise DataError('Margin request declined. Check access and try again.')
        return json.loads(response.read(2_000_000), parse_float=Decimal)
    except (HTTPException, OSError, ValueError):
        raise DataError('Could not read the margin source. Check the connection and certificate.') from None
    finally:
        connection.close()


def _gateway(path):
    try:
        context = ssl.create_default_context(cafile=os.environ.get('IBKR_GATEWAY_CA') or None)
    except (OSError, ValueError):
        raise DataError('Check the IBKR Gateway certificate file.') from None
    return _read(HTTPSConnection('localhost', 5000, timeout=5, context=context),
                 'GET', '/v1/api/portfolio/' + path)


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


def _prisma(request):
    key = os.environ.get('EUREX_CPME_API_KEY')
    if not key:
        raise DataError('Set EUREX_CPME_API_KEY to use the Eurex simulation.')
    return _read(HTTPSConnection('risk.developer.deutsche-boerse.com', timeout=8), 'POST',
                 '/prisma-margin-estimator-2-0-0/estimator',
                 headers={'X-DBP-APIKEY': key, 'Content-Type': 'application/json'}, body=json.dumps(request))


def prisma_initial(contract, side, *, fetch=_prisma):
    """A single outright, with no account, holdings, prices or portfolio quantity."""
    _known_product(contract)
    if type(side) is not int or side not in (-1, 1):
        raise DataError('Choose a long or short contract.')
    position = dict(line_no=1, product_id=contract.product, contract_date=int(contract.expiry.replace('-', '')),
                    net_ls_balance=side)
    response = fetch(dict(clearing_currency=contract.currency,
                          portfolio_components=[dict(type='etd_portfolio', etd_portfolio=[position])]))
    try:
        if (response.get('error') or response.get('errors') or response.get('rbm_margin')
                or response['clearing_currency'] != contract.currency):
            raise ValueError
        day = datetime.strptime(str(response['business_date']), '%Y%m%d').date()
        if day > datetime.now(timezone.utc).date() or day.isoformat() >= contract.expiry:
            raise ValueError
        row, = response['portfolio_margin']
        amount = decimal(row['initial_margin'])
        if amount <= 0:
            raise ValueError
        return day, amount
    except (TypeError, KeyError, AttributeError, ValueError, DataError):
        raise DataError('Eurex returned no verified initial margin for this expiry.') from None
